# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：python -m PyInstaller --clean --noconfirm EPD-nRF5-GUI.spec"""

from PyInstaller.utils.hooks import collect_all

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
)
