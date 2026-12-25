# AGENTS.md — EPD-nRF5-GUI 项目交接文档

> 面向接手本项目的 AI Agent / 开发者。目标是用最短时间建立完整上下文，避免重复踩坑。
> 本文件随 GitHub 仓库 `EPD-nRF5-GUI` 一起分发；本地运行产生的 `settings.json` 含设备 MAC 地址，**不入库**。

---

## 1. 项目概览

- **性质**：`tsl0922/EPD-nRF5` 固件（nRF51/nRF52 蓝牙电子墨水屏日历）的 Windows 桌面管理程序。
- **作者 / 项目地址 / 版本**：zhumin2 · https://github.com/zhumin2/EPD-nRF5-GUI · 1.0.0
  （`epd_gui.py` 顶部 `APP_*` 常量与 `EPD-nRF5-GUI.spec` 的 `VSVersionInfo` 需保持同步）
- **技术栈**：Python 3.11 + tkinter/ttk + Pillow + `bleak` + `windnd`（Windows 拖放）。
- **目标设备**：用户手头为 **4.2 寸 400×300 黑白红三色屏，driver=`03`（UC8176），`threeColor`**；
  程序同时兼容固件支持的其它尺寸/驱动（400×300、800×480、UC8159/SSD16xx 等）。
- **上游固件仓库**：https://github.com/tsl0922/EPD-nRF5 （本地克隆在 `F:/code/墨水屏项目/EPD-nRF5`，未做任何修改）
- **官方网页上位机参考**：https://tsl0922.github.io/EPD-nRF5 → `html/js/main.js`、`dithering.js`、`rle.js`
- **运行环境**：Windows；本机 Python 在 `%LOCALAPPDATA%\Programs\Python\Python311\python.exe`，
  `run.bat` 为纯 ASCII + CRLF，双击即可启动。

---

## 2. 目录结构与职责

| 文件 | 职责 |
|---|---|
| `epd_gui.py` | 主程序。tkinter UI（滚动容器 + Notebook 两页签「蓝牙传图」「时钟 / 日历表盘」）、事件轮询、图像处理调度、轮播状态机、表盘自动更新定时器 |
| `epd_ble.py` | `BleController`：独立线程跑 asyncio + bleak；扫描/连接/自动重连/通知解析/命令发送/图片分片发送 |
| `epd_image.py` | 移植自官方 JS 的图像处理：颜色模式、抖动算法、像素打包、`process_pixels`、RLE 压缩、MTU 分包、`build_write_payload`、`convert_uc8159` |
| `epd_faces.py` | 11 套黑白红三色表盘渲染器（6 时钟 + 5 日历）；含七段数码管、指针钟、农历/月历/周历计算 |
| `epd_dialogs.py` | 「完整配置…」对话框（11 个 TSpinbox + 2 个 Combobox，编辑 13 字节 `epd_config_t`）与「批量轮播…」对话框 |
| `epd_settings.py` | `settings.json` 读写与默认值 |
| `run.bat` | Windows 启动脚本（纯 ASCII + CRLF，勿改成 LF 或中文） |
| `requirements.txt` | `bleak>=0.22`、`Pillow>=10.0`、`windnd` |
| `README.md` | 用户使用说明、连接稳定性分析、固件自动走时机制 |
| `表盘样式总览.png` | 11 种版面效果图（供视觉核对） |
| `agents.md` | 本交接文档 |
| `LICENSE` | GPL-3.0（与上游 EPD-nRF5 一致，移植了上游 JS 算法） |
| `.gitignore` | 排除 `__pycache__`、`settings.json`、`*.miora`、`build/`、`dist/`、临时测试文件 |
| `.gitattributes` | `*.bat text eol=crlf`，保证 `run.bat` 在 Windows 检出为 CRLF |
| `EPD-nRF5-GUI.spec` | PyInstaller 单文件打包配置（`--collect-all winrt`） |
| `assets/icon.ico` | 应用图标 |

### 打包为 exe
- `python -m PyInstaller --clean --noconfirm EPD-nRF5-GUI.spec` → `dist/EPD-nRF5-GUI.exe`（约 31 MB）。
- **关键坑**：bleak 3.x 在 Windows 依赖 `winrt` 投影包与 `_table.pywinrt` 运行时按名加载，
  必须 `collect_all('winrt')` + 显式 hiddenimports，否则冻结后 BLE 扫描/连接失败；
  已用独立自检 exe 验证 `BleakScannerWinRT` 可用且能扫到设备。
- `epd_settings.settings_path()` 在 `sys.frozen` 时用 `sys.executable` 所在目录，
  使 `settings.json` 与 exe 同目录持久化（不能用 `__file__`，onefile 下指向临时解压目录）。
| `settings.json` | 运行时生成，含设备 MAC / 本地偏好；**加入 .gitignore，不上传** |

---

## 3. 固件协议速查（已核对源码）

### 3.1 GATT
- Service UUID：`62750001-d828-918d-fb46-b6c11c675aec`（`BLE_UUID_EPD_SVC = 0x0001`）
- Command 特征：`62750002-d828-918d-fb46-b6c11c675aec`（write + notify）
- Version 特征：`62750003-d828-918d-fb46-b6c11c675aec`（read；单字节 `0x1a`，或旧版 ASCII）

### 3.2 命令字（`EPD/EPD_service.h`）
```
0x00 SET_PINS       0x01 INIT           0x02 CLEAR         0x03 SEND_COMMAND
0x04 SEND_DATA      0x05 REFRESH        0x06 SLEEP         0x20 SET_TIME
0x21 SET_WEEK_START 0x30 WRITE_IMAGE    0x90 SET_CONFIG    0x91 SYS_RESET
0x92 SYS_SLEEP      0x99 CFG_ERASE
```
- **发图序列**：`INIT(0x01, [driver_id])` → `WRITE_IMG(0x30) × N` → `REFRESH(0x05)`。
  发完刷新期间固件 `EPD_WaitBusy` 纯 busy-loop 阻塞数秒，此时不要立刻操作设备。
- **`WRITE_IMG` 包格式**：`p_data[0]=0x30, p_data[1]=flag, p_data[2:]=data`；
  flag `bit0` 0=黑/1=红，`bit1` first，`bit2` RLE。
- **`SET_TIME(0x20)`**：6 字节 `[ts>>24, ts>>16, ts>>8, ts, tz(int8 小时), mode]`；
  固件 `timestamp += tz*3600` 后保存并立即强制全刷。`mode`: 0=图片/1=日历/2=时钟。
- **`SET_CONFIG(0x90)`**：`p_data[1:]` 为 `epd_config_t`（13 字节），写入 FDS 闪存。

### 3.3 通知（连接订阅 CCCD 后）
1. **第 1 条**：完整 `epd_config_t`（13 字节）：
   `0-6` 引脚、`7` model_id、`8` wakeup_pin、`9` led_pin、`10` en_pin、`11` display_mode、`12` week_start。
2. 后续文本通知：`"mtu=244 rle=1"`（空格分隔，用正则 `mtu=\s*(\d+)` 解析）、`"t=<timestamp>"`、
   以及 `ble_epd_on_timer` / 其他调试文本。
   - `t=` 上报的是**本地化伪时间戳**（UTC + 时区偏移），显示前必须减掉本机 `utcoffset()`，
     与官方 JS `t + new Date().getTimezoneOffset()*60` 等价；GUI 已按此处理并输出与本机时间差。
3. `_msg_index` 在每次连接/断开时归零，用于区分第 1 条配置通知与文本通知。

### 3.4 固件自带自动走时（重要，勿再误判）
- `main.c`：`CLOCK_TIMER_INTERVAL = 1000ms` 重复 app_timer，每秒 `m_timestamp++` 并调用
  `ble_epd_on_timer(&m_epd, m_timestamp, false)`。
- `EPD/EPD_service.c:431` `ble_epd_on_timer`：
  `MODE_CALENDAR` 且 `timestamp % 86400 == 0`（本地 0 点）、`MODE_CLOCK` 且 `timestamp % 60 == 0`（每分钟）
  时投调度事件 → 主循环 `epd_gui_update` → `GUI/GUI.c` `DrawGUI` 全刷 + 屏休眠 + 喂狗。
- `display_mode` 写 FDS 闪存，掉电保留；但 **`m_timestamp` 是 RAM 变量，初值 `1735689600`（2025-01-01 UTC）**，
  断电/复位后需重新校时，画面显示 "SYNC TIME!"；看门狗复位强制回到日历模式。
- **图片模式（0）不触发任何定时刷新**。这就是"自定义表盘必须靠桌面程序定时重发"的原因。
- 官方明确提示时钟模式每分钟全刷"不建议长期开启"（多用于修复残影）；日历模式一天只刷一次。

### 3.5 已知固件稳定性问题
| 参数 | 值 | 影响 |
|---|---|---|
| `CONN_SUP_TIMEOUT` (`main.c`) | 430 ms | 极短，Windows 蓝牙栈易误判掉线；治本是改到 ~4000 ms（需重编译固件） |
| `EPD_WaitBusy` | 纯 busy-loop | 刷屏时阻塞数秒，与 430ms 叠加导致"发完图就断" |
| `APP_ADV_TIMEOUT_IN_SECONDS` | 120 s | 广播超时后进 idle/深睡，表现为"断线连不回来" |

GUI 侧缓解：自动重连（1/2/4/8… 退避，最多 8 次，可关）、断线复位 busy 但保留已处理图片数据、
连接半途失败彻底清理、MTU 同步固件上报值。

---

## 4. 关键实现细节

### 4.1 线程与事件模型
- `BleController` 在 daemon 线程运行独立 asyncio loop；所有 BLE 操作通过 `run(coro)` 提交。
- 回调 `_on_notify` / `_on_disconnected` 把事件 `emit(kind, *args)` 进 `queue.Queue`；
  `App._poll_events()` 每 80ms 在主线程轮询并分发到 `_handle_event()`。
- 图片处理在 `ThreadPoolExecutor` 中执行，用 `preview_gen` 代际号丢弃过期结果，
  避免换图/改参数/拖视图期间的旧任务覆盖最新 `processed`。

### 4.2 图像处理（`epd_image.py`）
- 颜色模式：`blackWhiteColor` / `threeColor` / `fourColor` / `sixColor`；
  抖动：`Floyd-Steinberg` / `Atkinson` / `Stucki` / `Jarvis` / `Bayer` / `none`，带强度与对比度。
- 取景：以 `Image.Transform.EXTENT` + BICUBIC 缩放裁剪，白边填充，输出恒为目标尺寸；
  缩放锚点补偿 `(f-1)/2`；平移 `view_ox += dx/sw`、`view_oy += dy/sh`（**加号，与拖拽方向一致**）。
- RLE：`0x80|(count-3)` 行程码、`count-1` literal 码；按完整码字边界适配 MTU，
  固件有 256 字节输出缓冲并用 `src_pos` 续传。

### 4.3 表盘与自动更新（`epd_faces.py` + `epd_gui.py`）
- 11 套版面仅用黑/白/红三色绘制，红底统一配白字；黑白屏降级时 `red=(0,0,0)` 变黑底白字，
  不会出现黑字写黑底。按实际画布尺寸重新排版（400×300 / 800×480 已验证）。
- 经 `process_pixels(..., alg="none")` 送入既有发送链路（不做抖动以保纯色块）。
- **常驻走时定时器** `_face_clock_schedule()` 对齐整分，与是否连接/是否自动发送无关：
  桌面预览每分钟重绘；`_face_tick()` 按类型决定发送（时钟按所选间隔整分/整点，日历仅跨天）。
- **统一发送入口 `_face_try_send(reason)`**：
  - 未连接 → 仅预览；busy/轮播 → 15 秒后 `_face_retry`；
  - 护屏节流 `gap = max(45, interval_seconds - 20)`，挡掉整分定时 / 重连补发 / 忙碌补发挤在同一分钟重复全刷；
  - **只有真正发起发送才记 `_face_last_sent_date` / `_face_last_sent_ts`**（否则补发失败会让日历表盘当天不再重试）。
- 间隔档位：`1 / 2 / 5 / 10 / 30 分钟 / 1 小时`；1 分钟档界面提示建议 5 分钟以上护屏。
- **与固件原生模式互斥**：`on_firmware_mode(mode)`（设备控制区按钮 + 表盘页「同步设备时间」统一入口）
  切到固件日历/时钟前会关闭 `face_auto_var`、取消补发定时器，避免桌面端定时图片把固件界面覆盖；
  重新勾选「自动更新时间/日期」即恢复自定义表盘发送。

---

## 5. 踩坑记录（勿重复犯）

1. **`WRITE_IMG` 必须带 `0x30` 命令字**：早期漏加导致控制字节被固件当命令解析，设备重启日历。
2. **MTU 通知格式是 `"mtu=244 rle=1"`**（空格分隔），不是逗号；用正则 `re.match(r"mtu=\s*(\d+)", text)`。
3. **平移方向**：`view_ox += dx/sw`（加号）。曾误写成减号，用户反馈左右/上下全反。
4. **`StringVar` 没有 `configure()`**：需要改颜色时保存 `status_label` 并对 Label 调用 `configure(foreground=...)`。
5. **`run.bat` 必须纯 ASCII + CRLF**：LF 换行或中文会导致 cmd 解析错乱/乱码。
6. **预览不出 / "未选择图片"**：filetypes 用标准多元组；打开后立即更新文件名/日志/进度；
   预览 `_show_preview` 按 canvas 实际尺寸缩放并缓存 `_preview_image`，`<Configure>` 重绘。
7. **过期结果覆盖**：所有异步预览回调必须校验 `preview_gen` 与当前代际一致。
8. **设备时间差 8 小时**：`t=` 是加了时区偏移的伪时间戳，解析要减本机 `utcoffset()`。
9. **`t=` 解析只在 `INIT` 时上报**：每次发图都会发 `INIT`，所以日志会周期性出现设备时间。
10. **固件走时 ≠ 自定义表盘走时**：原生模式固件自己走时；11 套自定义表盘走图片通道，
    依赖本程序常驻 + 保持连接。对外描述务必区分这两种机制。

---

## 6. 当前状态与待验证项

**已完成**：连接/扫描/自动重连、设备控制全套命令、完整配置读写、驱动与引脚配置、
图片预览取景与 6 抖动/4 颜色模式、RLE/MTU 分包、批量轮播、拖放、日志导出、设置记忆、
11 套三色表盘 + 常驻自动更新 + 护屏节流、原生模式互斥切换。

**自动化测试已覆盖**（均为无真机的 GUI/事件/数据层回归）：
语法检查、GUI 初始化与关闭、事件分发、`0x30` 命令字与发送序列、6 算法 × 4 模式 × RLE 往返、
11 版面 × 3 尺寸三色打包/解码与黑白降级、取景变换、设置往返、P1 命令字节、
轮播连发与停止、设备时间解析、模式提示、固件模式互斥、护屏节流与补发失败不误记。
测试脚本为临时文件，跑完即删；源码目录保持干净。

**待真机验证**：
- 真实 BLE 连接下 11 种版面在三色屏的实际观感；
- 自动更新在刷屏 busy 阻塞期间的表现与护屏节流日志；
- 完整配置写入后重启是否生效；
- 频繁断连是否可由调小「确认间隔」缓解（治本需改固件 `CONN_SUP_TIMEOUT`）。

**用户已明确的选择**：**暂不修改固件**（原生多套 UI 方案已评估并记录在项目日志，未实施）。
如需做：复用 `display_mode` 高 4 位存 style，`display_mode=(style<<4)|mode`，固件改 3 处
（`ble_epd_on_timer`/`epd_gui_update` 取 `&0x0F`、`gui_data_t` 加 `style`、`DrawGUI` 二级分派）；
配置仍 13 字节、旧版网页向后兼容；可用 `emulator.c` + Makefile（MSYS2 mingw-w64-gcc）在 PC 出效果图，
再用 Keil 5.36 + J-Link/DAPLink 或 BLE DFU OTA 烧录。

---

## 7. 开发约定

- 修改后至少跑 `python -m py_compile epd_*.py`，并用无真机 GUI 回归验证事件与定时器行为。
- 所有临时测试脚本以 `_test_*_tmp.py` 命名，验证完删除；不要留 `__pycache__` / `settings.json` 在仓库中。
- 不要覆盖用户本地 `settings.json` 的个性化选择（版面、自动刷新开关、设备 MAC 等）。
- 涉及 BLE 命令字/协议变更时先核对上游 `EPD-nRF5/EPD/EPD_service.h` 与 `EPD_service.c`，不要凭猜测。
- 上游固件源码是只读参考，本仓库不包含固件副本。
