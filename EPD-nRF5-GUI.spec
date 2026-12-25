# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：python -m PyInstaller --clean --noconfirm EPD-nRF5-GUI.spec"""

from PyInstaller.utils.hooks import collect_all
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable,
    VarFileInfo, VarStruct, VSVersionInfo,
)

# 与 epd_gui.py 中的 APP_* 常量保持一致
APP_VERSION = "1.0.0"
APP_AUTHOR = "zhumin2"
APP_GITHUB = "https://github.com/zhumin2/EPD-nRF5-GUI"
APP_FIRMWARE = "https://github.com/tsl0922/EPD-nRF5"

version_info = VSVersionInfo(
    ffi=FixedFileInfo(
        filevers=(1, 0, 0, 0),
        prodvers=(1, 0, 0, 0),
    ),
    kids=[
        StringFileInfo([
            StringTable("040904B0", [
                StringStruct("CompanyName", APP_AUTHOR),
                StringStruct("FileDescription",
                             "EPD-nRF5 蓝牙墨水屏管理器 by %s" % APP_AUTHOR),
                StringStruct("FileVersion", APP_VERSION),
                StringStruct("InternalName", "EPD-nRF5-GUI"),
                StringStruct("LegalCopyright",
                             "Copyright (C) 2026 %s | GPL-3.0" % APP_AUTHOR),
                StringStruct("OriginalFilename", "EPD-nRF5-GUI.exe"),
                StringStruct("ProductName", "EPD-nRF5-GUI"),
                StringStruct("ProductVersion", APP_VERSION),
                StringStruct("Comments", "GitHub: " + APP_GITHUB),
                StringStruct("ProjectURL", APP_GITHUB),
                StringStruct("FirmwareURL", APP_FIRMWARE),
            ])
        ]),
        VarFileInfo([VarStruct("Translation", [0x0409, 0x04B0])]),
    ],
)

# bleak 3.x 在 Windows 走 winrt 后端，投影包与 _table.pywinrt 是运行时按名加载的，
# 必须完整收集，否则冻结后 BLE 扫描/连接会失败。
winrt_datas, winrt_binaries, winrt_hidden = collect_all("winrt")

a = Analysis(
    ["epd_gui.py"],
    pathex=[],
    binaries=winrt_binaries,
    datas=winrt_datas + [("assets/icon.ico", "assets")],
    hiddenimports=winrt_hidden + [
        "windnd",
        "bleak.backends.winrt.client",
        "bleak.backends.winrt.scanner",
        "bleak.backends.winrt.util",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="EPD-nRF5-GUI",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon="assets/icon.ico",
    version=version_info,
)
