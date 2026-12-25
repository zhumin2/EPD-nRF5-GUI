# -*- coding: utf-8 -*-
"""
epd_settings.py — 本地偏好持久化

把上次使用的设备、驱动、图片与各项参数保存到 settings.json，
下次启动时自动恢复。读写失败一律静默降级，不影响主程序。
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict

DEFAULTS: Dict[str, Any] = {
    "address": "",
    "device_name": "",
    "driver": "01",
    "pins": "",
    "canvas_size": "4.2_400_300",
    "mode_index": 0,
    "alg_index": 0,
    "strength": 1.0,
    "contrast": 1.2,
    "mtu": 20,
    "interleaved": 50,
    "auto_reconnect": True,
    "week_start": 0,
    "image_path": "",
    "auto_load_image": True,
    "playlist": [],
    "playlist_interval": 300,
    "face_id": "clock_seg",
    "face_auto": True,
    "face_interval": 60,
}


def default_settings() -> Dict[str, Any]:
    return dict(DEFAULTS)


def settings_path() -> str:
    # 单文件 exe 冻结运行时 __file__ 指向临时解压目录，必须用 exe 所在目录
    # 才能把用户偏好持久化下来；源码运行时仍放在脚本目录。
    if getattr(sys, "frozen", False):
        base = os.path.dirname(os.path.abspath(sys.executable))
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "settings.json")


def load_settings(path: str = "") -> Dict[str, Any]:
    """读取设置；损坏或缺失时返回默认值（逐键合并，兼容旧版本文件）。"""
    result = default_settings()
    try:
        with open(path or settings_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            for key, default in DEFAULTS.items():
                if key in data and isinstance(data[key], type(default)):
                    result[key] = data[key]
    except Exception:
        pass
    return result


def save_settings(data: Dict[str, Any], path: str = "") -> bool:
    """写入设置，返回是否成功。"""
    try:
        clean = {k: data.get(k, v) for k, v in DEFAULTS.items()}
        with open(path or settings_path(), "w", encoding="utf-8") as f:
            json.dump(clean, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False
