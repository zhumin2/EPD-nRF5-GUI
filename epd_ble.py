# -*- coding: utf-8 -*-
"""
epd_ble.py — BLE 通信模块

基于 bleak 与固件私有 GATT 服务通信，完整复刻官方 Web Bluetooth 上位机的协议。

服务/特征值 UUID（与 EPD_service.h 中 128 位 UUID 的小端表示一致）:
  Service : 62750001-d828-918d-fb46-b6c11c675aec
  Command : 62750002-d828-918d-fb46-b6c11c675aec  (write + notify)
  Version : 62750003-d828-918d-fb46-b6c11c675aec  (read)

架构:
  BleController 在独立线程中运行 asyncio 事件循环；所有 BLE 操作作为协程提交；
  设备通知、连接状态、进度等通过线程安全队列 events 送回 GUI 主线程轮询处理。
"""
from __future__ import annotations

import asyncio
import queue
import re
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

from bleak import BleakClient, BleakScanner

from epd_image import (build_write_payload, convert_uc8159,
                       rle_compress_mtu)

SERVICE_UUID = "62750001-d828-918d-fb46-b6c11c675aec"
CHAR_UUID = "62750002-d828-918d-fb46-b6c11c675aec"
VERSION_UUID = "62750003-d828-918d-fb46-b6c11c675aec"

# EPD_CMDS (EPD_service.h)
CMD_SET_PINS = 0x00
CMD_INIT = 0x01
CMD_CLEAR = 0x02
CMD_SEND_COMMAND = 0x03
CMD_SEND_DATA = 0x04
CMD_REFRESH = 0x05
CMD_SLEEP = 0x06
CMD_SET_TIME = 0x20
CMD_SET_WEEK_START = 0x21
CMD_WRITE_IMG = 0x30
CMD_SET_CONFIG = 0x90
CMD_SYS_RESET = 0x91
CMD_SYS_SLEEP = 0x92
CMD_CFG_ERASE = 0x99

# 使用 4bpp 色值打包的 UC8159 系列驱动
UC8159_DRIVERS = {"08", "09", "0e", "0f"}

# 自动重连：最多尝试次数，退避间隔 1/2/4/8/8... 秒
RECONNECT_MAX_ATTEMPTS = 8


def parse_hex(text: str) -> bytes:
    """把十六进制字符串解析为字节，忽略空格与 0x 前缀。"""
    cleaned = text.replace(" ", "").replace("0x", "").replace("0X", "")
    if len(cleaned) % 2:
        cleaned = "0" + cleaned
    try:
        return bytes.fromhex(cleaned)
    except ValueError as exc:
        raise ValueError("十六进制格式无效: %s" % text) from exc


class BleController:
    """在后台线程管理 asyncio 事件循环与 BLE 连接。"""

    def __init__(self) -> None:
        self.events: "queue.Queue[tuple]" = queue.Queue()
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop_thread,
                                        name="ble-loop", daemon=True)
        self.client: Optional[BleakClient] = None
        self.epd_char = None
        self.connected = False
        self.mtu = 20
        self.rle_support = False
        self.interleaved = 50
        self.config_pins = ""
        self.config_driver = ""
        # 固件订阅 CCCD 时会主动发完整的 epd_config_t（13 字节）
        self.full_config = bytes(13)
        self._msg_index = 0
        self._busy = False
        # 连接稳定性相关状态
        self.auto_reconnect = True
        self._last_address = ""
        self._last_name = ""
        self._intentional_disconnect = False
        self._closing = False
        self._reconnect_task: Optional[asyncio.Task] = None

    # ------------------------------------------------------------------
    # 事件循环管理
    # ------------------------------------------------------------------
    def start(self) -> None:
        if not self._thread.is_alive():
            self._thread.start()

    def stop(self) -> None:
        self._closing = True
        try:
            self.run(self._disconnect())
        except Exception:
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)

    def set_auto_reconnect(self, enabled: bool) -> None:
        """由 GUI 复选框调用；关闭时可取消进行中的重连任务。"""
        self.auto_reconnect = bool(enabled)
        if not enabled and self._reconnect_task is not None:
            try:
                self._loop.call_soon_threadsafe(self._reconnect_task.cancel)
            except Exception:
                pass

    def _loop_thread(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def run(self, coro) -> "asyncio.Future":
        """把协程提交到后台事件循环执行；异常统一转成 error 事件。"""
        async def wrapper():
            try:
                await coro
            except Exception as exc:  # noqa: BLE001 - 需要把所有异常反馈到界面
                self.emit("error", str(exc))
        return asyncio.run_coroutine_threadsafe(wrapper(), self._loop)

    def emit(self, kind: str, *args: Any) -> None:
        self.events.put((kind, args))

    # ------------------------------------------------------------------
    # 通知与断开回调（运行在 asyncio 线程）
    # ------------------------------------------------------------------
    def _on_notify(self, characteristic, data: bytearray) -> None:
        raw = bytes(data)
        idx = self._msg_index
        self._msg_index += 1
        if idx == 0:
            # 配置通知内容就是完整的 epd_config_t（13 字节）:
            # 0-6 引脚, 7 model_id, 8 wakeup_pin, 9 led_pin,
            # 10 en_pin, 11 display_mode, 12 week_start
            cfg = bytes(raw[:13]) + bytes(max(0, 13 - len(raw)))
            self.full_config = cfg
            self.config_pins = raw[:7].hex()
            if len(raw) > 10:
                self.config_pins += raw[10:11].hex()
            self.config_driver = raw[7:8].hex() if len(raw) > 7 else ""
            self.emit("notify_config", self.config_pins, self.config_driver)
            self.emit("full_config", cfg.hex())
            return
        try:
            text = raw.decode("utf-8", errors="replace")
        except Exception:
            text = ""
        self.emit("notify_text", text)
        if text.startswith("mtu=") and len(text) > 4:
            # 固件发来的格式是 "mtu=244 rle=1"（空格分隔），不是逗号。
            # 用正则提取首个整数，等价于 JS 的 parseInt（遇到非数字即停）。
            m = re.match(r"mtu=\s*(\d+)", text)
            if m:
                self.mtu = int(m.group(1))
                self.emit("mtu_detected", self.mtu)
                self.emit("log", "MTU 已更新为 %d" % self.mtu)
            if "rle=1" in text:
                self.rle_support = True
                self.emit("log", "设备支持 RLE 压缩传输")
        elif text.startswith("t=") and len(text) > 2:
            # 固件 SET_TIME 时把 UTC 时间戳加上了时区偏移再保存
            # (EPD_service.c: timestamp += tz * 3600)，所以这里上报的是
            # "本地化伪时间戳"，需要先减掉本机时区偏移才能正确显示。
            # 与官方网页 JS 一致：t + new Date().getTimezoneOffset() * 60
            try:
                t = int(text[2:])
                offset = datetime.now().astimezone().utcoffset().total_seconds()
                local = datetime.fromtimestamp(t - offset)
                delta = (local - datetime.now()).total_seconds()
                self.emit("log", "设备时间: %s（与本机相差 %+.1f 秒）" %
                          (local.strftime("%Y-%m-%d %H:%M:%S"), delta))
            except (ValueError, OverflowError, OSError):
                pass

    def _on_disconnected(self, client: BleakClient) -> None:
        intentional = self._intentional_disconnect
        self._intentional_disconnect = False
        was_connected = self.connected
        self.connected = False
        self.client = None
        self.epd_char = None
        self._msg_index = 0
        reason = "本机主动断开" if intentional else "链路超时 / 设备侧断开"
        self.emit("connected", False, reason)
        self.emit("log", "[%s] 连接已断开（%s）" %
                  (time.strftime("%H:%M:%S"), reason))
        if was_connected and not intentional:
            self.emit("log", "提示: 墨水屏刷新期间固件会长时间阻塞，"
                             "易触发 430ms 连接监控超时")
        if (self.auto_reconnect and not intentional and not self._closing
                and self._last_address):
            self._schedule_reconnect()

    def _schedule_reconnect(self) -> None:
        if self._reconnect_task is not None and not self._reconnect_task.done():
            return
        self._reconnect_task = self._loop.create_task(self._auto_reconnect())

    async def _auto_reconnect(self) -> None:
        """断线后按退避间隔尝试重连；刷屏阻塞期间设备可能不响应连接。"""
        try:
            for attempt in range(1, RECONNECT_MAX_ATTEMPTS + 1):
                await asyncio.sleep(min(2 ** (attempt - 1), 8))
                if self.connected or self._closing or self._intentional_disconnect:
                    return
                self.emit("log", "自动重连 %d/%d…" %
                          (attempt, RECONNECT_MAX_ATTEMPTS))
                try:
                    await self._connect(self._last_address, self._last_name)
                    self.emit("log", "自动重连成功")
                    return
                except Exception as exc:  # noqa: BLE001
                    self.emit("log", "自动重连失败: %s" % exc)
            self.emit("log", "自动重连已放弃，请手动点「连接」")
        finally:
            self._reconnect_task = None

    # ------------------------------------------------------------------
    # 扫描 / 连接 / 断开
    # ------------------------------------------------------------------
    async def _scan(self, timeout: float = 5.0) -> None:
        self.emit("log", "正在扫描附近的墨水屏设备（约 %g 秒）…" % timeout)
        devices: Dict[str, str] = {}
        try:
            found = await BleakScanner.discover(timeout=timeout,
                                                service_uuids=[SERVICE_UUID])
            for d in found:
                devices[d.address] = d.name or "未知设备"
        except Exception:
            found = []
        if not devices:
            # 某些适配器无法按服务 UUID 过滤，回退到全量扫描
            try:
                found = await BleakScanner.discover(timeout=timeout)
                for d in found:
                    devices[d.address] = d.name or "未知设备"
            except Exception:
                pass
        result: List[Dict[str, str]] = [
            {"name": name, "address": addr} for addr, name in devices.items()
        ]
        self.emit("devices", result)
        self.emit("log", "扫描完成，发现 %d 个设备" % len(result))

    def scan(self, timeout: float = 5.0) -> None:
        self.run(self._scan(timeout))

    async def _connect(self, address: str, name: str = "") -> None:
        self.emit("log", "正在连接: %s" % (name or address))
        client = BleakClient(address,
                             disconnected_callback=self._on_disconnected)
        try:
            await client.connect()
            self.client = client

            char = client.services.get_characteristic(CHAR_UUID)
            if char is None:
                raise RuntimeError("未找到命令特征值，请确认设备是否为 EPD-nRF5 固件")
            self.epd_char = char

            # 读取固件版本
            try:
                ver_char = client.services.get_characteristic(VERSION_UUID)
                if ver_char is not None:
                    raw = await client.read_gatt_char(ver_char)
                    if len(raw) > 1:
                        version = raw.decode("utf-8", errors="replace")
                    elif len(raw) == 1:
                        version = "%d.%d" % (raw[0] >> 4, raw[0] & 0x0F)
                    else:
                        version = "未知"
                    self.emit("log", "固件版本: %s" % version)
            except Exception as exc:  # noqa: BLE001
                self.emit("log", "读取固件版本失败: %s" % exc)

            await client.start_notify(self.epd_char, self._on_notify)
            self._msg_index = 0
            self.connected = True
            self._last_address, self._last_name = address, name
            self.emit("connected", True, name or address)
            await self._write(CMD_INIT)
            self.emit("log", "初始化指令已发送，连接就绪")
        except Exception:
            # 连接半途失败必须清理，否则设备端认为已连接而上位机状态不一致，
            # 后续连接会失败或立刻触发断开。
            try:
                if client.is_connected:
                    # 标记为主动清理，避免断开回调误报"链路超时"并重复调度重连
                    self._intentional_disconnect = True
                    await client.disconnect()
            except Exception:
                pass
            self.client = None
            self.epd_char = None
            self.connected = False
            self.emit("connected", False, "连接流程未完成")
            raise

    def connect(self, address: str, name: str = "") -> None:
        self.run(self._connect(address, name))

    async def _disconnect(self) -> None:
        self._intentional_disconnect = True
        if self.client is not None:
            try:
                await self.client.disconnect()
            except Exception:
                pass
        self.client = None
        self.epd_char = None
        self.connected = False
        self._msg_index = 0
        # 断线日志由 _on_disconnected 统一输出；这里只兜底同步界面状态
        self.emit("connected", False, "本机主动断开")

    def disconnect(self) -> None:
        self.run(self._disconnect())

    # ------------------------------------------------------------------
    # 基础写入
    # ------------------------------------------------------------------
    async def _write(self, cmd: int, data: bytes = b"",
                     with_response: bool = True) -> None:
        if self.client is None or not self.client.is_connected:
            raise RuntimeError("设备未连接（若刚发送过图片，屏幕刷新期间可能短暂断开）")
        payload = bytes([cmd]) + bytes(data)
        await self.client.write_gatt_char(self.epd_char, payload,
                                          response=with_response)

    def command(self, cmd: int, data: bytes = b"") -> None:
        self.run(self._write(cmd, data))

    def clear(self) -> None:
        self.run(self._write(CMD_CLEAR))

    def sys_sleep(self) -> None:
        self.run(self._write(CMD_SYS_SLEEP))

    def sys_reset(self) -> None:
        self.run(self._write(CMD_SYS_RESET))

    def cfg_erase(self) -> None:
        self.run(self._write(CMD_CFG_ERASE))

    def epd_sleep(self) -> None:
        """仅让墨水屏进入休眠（不休眠 MCU，仍可保持 BLE 连接）。"""
        self.run(self._write(CMD_SLEEP))

    def set_week_start(self, day: int) -> None:
        """周起始日: 0=周日, 1=周一, ... 6=周六。"""
        self.run(self._write(CMD_SET_WEEK_START, bytes([day & 0xFF])))

    def set_full_config(self, config_hex: str) -> None:
        """写入完整的 epd_config_t（13 字节十六进制字符串）。"""
        async def task():
            data = parse_hex(config_hex)
            if len(data) != 13:
                raise ValueError("完整配置必须是 13 字节，当前 %d 字节" % len(data))
            await self._write(CMD_SET_CONFIG, data)
            self.full_config = data
            self.emit("log", "完整配置已写入（13 字节），建议重启设备生效")
        self.run(task())

    def set_driver(self, pins_hex: str, driver_hex: str) -> None:
        async def task():
            await self._write(CMD_SET_PINS, parse_hex(pins_hex))
            await self._write(CMD_INIT, parse_hex(driver_hex))
            self.emit("log", "驱动与引脚配置已写入")
        self.run(task())

    def sync_time(self, mode: int) -> None:
        """mode: 1=日历模式, 2=时钟模式(全刷, 用于修复残影)。"""
        async def task():
            ts = int(time.time())
            offset = datetime.now().astimezone().utcoffset().total_seconds() / 3600
            tz = int(round(offset)) & 0xFF
            data = bytes([(ts >> 24) & 0xFF, (ts >> 16) & 0xFF,
                          (ts >> 8) & 0xFF, ts & 0xFF, tz, mode])
            await self._write(CMD_SET_TIME, data)
            self.emit("log", "时间已同步，屏幕刷新完成前请勿操作")
        self.run(task())

    # ------------------------------------------------------------------
    # 图像发送
    # ------------------------------------------------------------------
    async def _write_image(self, data: bytes, step: str = "bw") -> None:
        """按 MTU 分块发送一段图像数据，支持 RLE 与无响应交错写入。"""
        if self.client is None or not self.client.is_connected:
            raise RuntimeError("设备未连接")
        chunk_size = max(1, self.mtu - 2)
        rle_chunks = None
        if self.rle_support:
            rle_chunks = rle_compress_mtu(data, chunk_size)
        rle_len = sum(len(c) for c in rle_chunks) if rle_chunks else len(data)
        use_rle = self.rle_support and rle_chunks is not None and rle_len < len(data)
        total = len(rle_chunks) if use_rle else (len(data) + chunk_size - 1) // chunk_size
        step_text = "数据块" if step == "bw" else "红色块"
        no_reply = self.interleaved
        start = time.time()

        for i in range(total):
            chunk = rle_chunks[i] if use_rle else data[i * chunk_size:(i + 1) * chunk_size]
            # build_write_payload 只返回 [控制标志, 数据]，必须补上 WRITE_IMG
            # 命令字（官方 JS 的 write(WRITE_IMG, payload) 内部会拼接）。
            # 否则固件会把控制标志误当成命令执行（0x00=SET_PINS, 0x01=INIT,
            # 0x02=CLEAR），导致设备重启回日历、图像永远写不进 RAM。
            data_part = build_write_payload(
                chunk,
                is_bw=(step == "bw"),
                is_first=(i == 0),
                rle_supported=self.rle_support,
                use_rle=use_rle,
            )
            payload = bytes([CMD_WRITE_IMG]) + data_part
            if no_reply > 0:
                await self.client.write_gatt_char(self.epd_char, payload,
                                                  response=False)
                no_reply -= 1
            else:
                await self.client.write_gatt_char(self.epd_char, payload,
                                                  response=True)
                no_reply = self.interleaved
            if i % 4 == 0 or i == total - 1:
                self.emit("progress", "%s: %d/%d" % (step_text, i + 1, total),
                          time.time() - start)

    async def _send_image(self, processed: bytes, driver: str, mode: str) -> None:
        start = time.time()
        await self._write(CMD_INIT)
        self.emit("progress", "初始化屏幕…", 0.0)
        if mode == "threeColor":
            half = len(processed) // 2
            bw, red = processed[:half], processed[half:]
            if driver in UC8159_DRIVERS:
                await self._write_image(convert_uc8159(bw, red), "bw")
            else:
                await self._write_image(bw, "bw")
                await self._write_image(red, "red")
        elif mode == "blackWhiteColor":
            if driver in UC8159_DRIVERS:
                empty = bytes([0xFF]) * len(processed)
                await self._write_image(convert_uc8159(processed, empty), "bw")
            else:
                await self._write_image(processed, "bw")
        elif mode in ("fourColor", "sixColor"):
            await self._write_image(processed, "bw")
        else:
            raise RuntimeError("不支持的颜色模式: %s" % mode)
        await self._write(CMD_REFRESH)
        elapsed = time.time() - start
        self.emit("progress", "发送完成，耗时 %.1fs" % elapsed, elapsed)
        self.emit("image_done", elapsed)
        self.emit("log", "图片发送完成！耗时 %.1fs" % elapsed)
        self.emit("log", "屏幕刷新完成前请不要操作设备")

    def send_image(self, processed: bytes, driver: str, mode: str) -> None:
        self.run(self._send_image(processed, driver, mode))
