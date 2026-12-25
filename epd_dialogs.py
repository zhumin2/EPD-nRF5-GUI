# -*- coding: utf-8 -*-
"""
epd_dialogs.py — 完整配置对话框与批量轮播窗口

只负责界面与数据收集，通过传入的 app 实例调用主程序方法，
不反向 import epd_gui，避免循环依赖。
"""
from __future__ import annotations

import os
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk

# epd_config_t 字段顺序（EPD/EPD_config.h），共 13 字节
CONFIG_FIELDS = [
    ("mosi_pin", "MOSI 引脚"), ("sclk_pin", "SCLK 引脚"),
    ("cs_pin", "CS 引脚"), ("dc_pin", "DC 引脚"),
    ("rst_pin", "RST 引脚"), ("busy_pin", "BUSY 引脚"),
    ("bs_pin", "BS 引脚"), ("model_id", "驱动 ID"),
    ("wakeup_pin", "唤醒引脚"), ("led_pin", "LED 引脚"),
    ("en_pin", "使能引脚"),
]
DISPLAY_MODES = ["图片模式", "日历模式", "时钟模式"]
WEEK_DAYS = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"]


def open_config_dialog(app) -> None:
    """编辑并写入完整的 epd_config_t（13 字节）。"""
    if getattr(app, "_config_win", None) is not None and app._config_win.winfo_exists():
        app._config_win.lift()
        return
    win = tk.Toplevel(app.root)
    app._config_win = win
    win.title("完整设备配置")
    win.resizable(False, False)
    win.transient(app.root)

    note = ttk.Label(
        win, foreground="#555", wraplength=430,
        text="连接时固件会主动上报完整配置，下方显示的是设备上读到的值。"
             "唤醒/LED/使能引脚填错可能导致设备无法唤醒，请谨慎修改。")
    note.grid(row=0, column=0, columnspan=4, padx=12, pady=(12, 8), sticky="w")

    cfg = list(bytes(getattr(app.ble, "full_config", bytes(13)))[:13])
    cfg += [0] * (13 - len(cfg))
    spins = []
    for i, (_, label) in enumerate(CONFIG_FIELDS):
        r, c = divmod(i, 2)
        ttk.Label(win, text=label + ":").grid(
            row=1 + r, column=c * 2, sticky="e", padx=(12, 4), pady=3)
        var = tk.IntVar(value=cfg[i])
        ttk.Spinbox(win, from_=0, to=255, textvariable=var, width=7).grid(
            row=1 + r, column=c * 2 + 1, sticky="w", padx=(0, 12), pady=3)
        spins.append(var)

    last_row = 1 + (len(CONFIG_FIELDS) + 1) // 2
    ttk.Label(win, text="显示模式:").grid(row=last_row, column=0, sticky="e",
                                        padx=(12, 4), pady=3)
    mode_combo = ttk.Combobox(win, values=DISPLAY_MODES, width=10,
                              state="readonly")
    mode_combo.current(min(cfg[11], 2))
    mode_combo.grid(row=last_row, column=1, sticky="w", padx=(0, 12), pady=3)
    ttk.Label(win, text="周起始日:").grid(row=last_row, column=2, sticky="e",
                                        padx=(12, 4), pady=3)
    week_combo = ttk.Combobox(win, values=WEEK_DAYS, width=8, state="readonly")
    week_combo.current(min(cfg[12], 6))
    week_combo.grid(row=last_row, column=3, sticky="w", padx=(0, 12), pady=3)

    def collect():
        try:
            values = [int(v.get()) for v in spins]
        except Exception:
            messagebox.showerror("错误", "引脚值必须是 0-255 的整数")
            return None
        values += [DISPLAY_MODES.index(mode_combo.get()),
                   WEEK_DAYS.index(week_combo.get())]
        return bytes(values)

    def on_read():
        cur = list(bytes(getattr(app.ble, "full_config", bytes(13)))[:13])
        cur += [0] * (13 - len(cur))
        for v, x in zip(spins, cur):
            v.set(x)
        mode_combo.current(min(cur[11], 2))
        week_combo.current(min(cur[12], 6))
        app._log("已从连接缓存重新载入设备配置")

    def on_write():
        if not app.ble.connected:
            messagebox.showinfo("提示", "请先连接设备")
            return
        data = collect()
        if data is None:
            return
        if not messagebox.askyesno(
                "确认写入",
                "将写入完整配置（13 字节）到设备闪存。\n"
                "引脚配置错误可能导致设备无法正常工作，是否继续?"):
            return
        app.ble.set_full_config(data.hex())
        app._log("完整配置已提交: %s" % data.hex(" "))
        cb = getattr(app, "on_config_written", None)
        if cb:
            cb(data)

    bar = ttk.Frame(win)
    bar.grid(row=last_row + 1, column=0, columnspan=4, pady=(14, 12))
    ttk.Button(bar, text="重新读取", command=on_read, width=10).pack(
        side=tk.LEFT, padx=4)
    ttk.Button(bar, text="写入设备", command=on_write, width=10).pack(
        side=tk.LEFT, padx=4)
    ttk.Button(bar, text="关闭", command=win.destroy, width=10).pack(
        side=tk.LEFT, padx=4)


def open_playlist_dialog(app) -> None:
    """批量轮播窗口：图片列表、间隔、开始/停止。"""
    if getattr(app, "_playlist_win", None) is not None and app._playlist_win.winfo_exists():
        app._playlist_win.lift()
        return
    win = tk.Toplevel(app.root)
    app._playlist_win = win
    win.title("批量轮播")
    win.geometry("460x380")
    win.transient(app.root)

    ttk.Label(win, text="图片列表（按顺序循环发送）").pack(
        anchor="w", padx=12, pady=(12, 4))
    frame = ttk.Frame(win)
    frame.pack(fill=tk.BOTH, expand=True, padx=12)
    lb = tk.Listbox(frame, height=10)
    sb = ttk.Scrollbar(frame, command=lb.yview)
    lb.configure(yscrollcommand=sb.set)
    lb.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    sb.pack(side=tk.RIGHT, fill=tk.Y)

    def refresh():
        lb.delete(0, tk.END)
        for p in app.playlist:
            lb.insert(tk.END, os.path.basename(p))

    refresh()

    def add():
        paths = filedialog.askopenfilenames(
            title="添加图片",
            filetypes=[("图片", ("*.png", "*.jpg", "*.jpeg", "*.bmp", "*.webp")),
                       ("所有文件", ("*.*",))])
        for p in paths:
            if p not in app.playlist:
                app.playlist.append(p)
        refresh()

    def remove():
        sel = list(lb.curselection())
        for i in reversed(sel):
            app.playlist.pop(i)
        refresh()

    def clear():
        app.playlist.clear()
        refresh()

    tools = ttk.Frame(win)
    tools.pack(fill=tk.X, padx=12, pady=6)
    ttk.Button(tools, text="添加图片", command=add, width=11).pack(side=tk.LEFT)
    ttk.Button(tools, text="移除选中", command=remove, width=11).pack(
        side=tk.LEFT, padx=4)
    ttk.Button(tools, text="清空", command=clear, width=8).pack(side=tk.LEFT)

    opt = ttk.Frame(win)
    opt.pack(fill=tk.X, padx=12, pady=(2, 6))
    ttk.Label(opt, text="间隔(秒):").pack(side=tk.LEFT)
    interval = tk.IntVar(value=max(10, int(app.playlist_interval)))
    ttk.Spinbox(opt, from_=10, to=86400, textvariable=interval,
                width=8).pack(side=tk.LEFT, padx=(4, 12))
    ttk.Label(opt, text="从上次发送完成后计时").pack(side=tk.LEFT)

    status = tk.StringVar(value="未开始")
    ttk.Label(win, textvariable=status, foreground="#060").pack(
        anchor="w", padx=12)

    def start():
        if not app.playlist:
            messagebox.showinfo("提示", "请先添加图片")
            return
        if not app.ble.connected:
            messagebox.showinfo("提示", "请先连接设备")
            return
        app.playlist_interval = int(interval.get())
        app.playlist_start()
        status.set("轮播中 · 共 %d 张" % len(app.playlist))

    def stop():
        app.playlist_stop()
        status.set("已停止")

    bar = ttk.Frame(win)
    bar.pack(fill=tk.X, padx=12, pady=(8, 12))
    ttk.Button(bar, text="开始轮播", command=start, width=12).pack(side=tk.LEFT)
    ttk.Button(bar, text="停止", command=stop, width=10).pack(
        side=tk.LEFT, padx=4)
    ttk.Button(bar, text="关闭", command=win.destroy, width=10).pack(
        side=tk.RIGHT)
    app.playlist_status = status


def open_about_dialog(app, info: dict) -> None:
    """显示程序署名、版本、作者与 GitHub 项目地址。"""
    win = tk.Toplevel(app.root)
    win.title("关于 墨水屏管理器")
    win.resizable(False, False)
    win.transient(app.root)
    win.grab_set()

    def link_row(parent, label, url, row):
        ttk.Label(parent, text=label + ":").grid(
            row=row, column=0, sticky="e", padx=(16, 6), pady=4)
        link = tk.Label(parent, text=url, fg="#0645ad", cursor="hand2",
                        font=("Segoe UI", 9, "underline"))
        link.grid(row=row, column=1, columnspan=2, sticky="w")
        link.bind("<Button-1>", lambda e, u=url: webbrowser.open(u))
        ttk.Button(parent, text="复制", width=6,
                   command=lambda u=url: (
                       win.clipboard_clear(), win.clipboard_append(u),
                       messagebox.showinfo("已复制", u, parent=win))
                   ).grid(row=row, column=3, padx=(8, 16))

    ttk.Label(win, text="墨水屏管理器 · EPD-nRF5",
              font=("Segoe UI", 13, "bold")).grid(
        row=0, column=0, columnspan=4, padx=16, pady=(16, 4), sticky="w")
    ttk.Label(win, text="版本 %s  |  作者: %s" %
              (info["version"], info["author"]),
              foreground="#555").grid(
        row=1, column=0, columnspan=4, padx=16, sticky="w")

    link_row(win, "项目地址", info["github"], 2)
    link_row(win, "上游固件", info["firmware"], 3)

    ttk.Label(win, text="适配 tsl0922/EPD-nRF5 蓝牙电子墨水屏固件协议\n"
                        "开源许可: GPL-3.0（与上游固件一致）",
              foreground="#555", justify=tk.LEFT).grid(
        row=4, column=0, columnspan=4, padx=16, pady=(12, 4), sticky="w")
    ttk.Button(win, text="关闭", width=10, command=win.destroy).grid(
        row=5, column=3, padx=(0, 16), pady=(6, 14), sticky="e")
    win.update_idletasks()
    x = app.root.winfo_rootx() + (app.root.winfo_width() - win.winfo_width()) // 2
    y = app.root.winfo_rooty() + (app.root.winfo_height() - win.winfo_height()) // 2
    win.geometry("+%d+%d" % (max(0, x), max(0, y)))
