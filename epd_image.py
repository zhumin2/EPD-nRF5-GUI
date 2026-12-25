# -*- coding: utf-8 -*-
"""
epd_image.py — 图像处理模块

移植自原项目 html/js/dithering.js 与 html/js/rle.js，
保持与固件上位机完全一致的抖动算法、像素打包格式与 RLE 压缩格式。

图像在内部统一表示为扁平的字节序列 pixels，格式为 RGBRGB...（行优先），
长度 = width * height * 3。
"""
from __future__ import annotations

import math
from typing import Iterable, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# 调色板
# ---------------------------------------------------------------------------
# 每项：(r, g, b, value)  value 为打包进屏幕 RAM 的色值
RGB_PALETTE: Tuple[Tuple[int, int, int, int], ...] = (
    (0, 0, 0, 0x00),        # 黑
    (255, 255, 255, 0x01),  # 白
    (255, 255, 0, 0x02),    # 黄
    (255, 0, 0, 0x03),      # 红
    (0, 0, 255, 0x05),      # 蓝
    (41, 204, 20, 0x06),    # 绿
)
FOUR_COLOR_PALETTE: Tuple[Tuple[int, int, int, int], ...] = (
    (0, 0, 0, 0x00),
    (255, 255, 255, 0x01),
    (255, 0, 0, 0x03),
    (255, 255, 0, 0x02),
)
THREE_COLOR_PALETTE: Tuple[Tuple[int, int, int, int], ...] = (
    (0, 0, 0, 0x00),
    (255, 255, 255, 0x01),
    (255, 0, 0, 0x02),
)

PALETTES = {
    "sixColor": RGB_PALETTE,
    "fourColor": FOUR_COLOR_PALETTE,
    "threeColor": THREE_COLOR_PALETTE,
    "blackWhiteColor": RGB_PALETTE,
}

MODES = ("blackWhiteColor", "threeColor", "fourColor", "sixColor")
ALGORITHMS = ("floydSteinberg", "atkinson", "bayer", "stucki", "jarvis", "none")


# ---------------------------------------------------------------------------
# 颜色距离（CIELAB）
# ---------------------------------------------------------------------------
def rgb_to_lab(r: float, g: float, b: float) -> Tuple[float, float, float]:
    r, g, b = r / 255.0, g / 255.0, b / 255.0
    r = ((r + 0.055) / 1.055) ** 2.4 if r > 0.04045 else r / 12.92
    g = ((g + 0.055) / 1.055) ** 2.4 if g > 0.04045 else g / 12.92
    b = ((b + 0.055) / 1.055) ** 2.4 if b > 0.04045 else b / 12.92
    r, g, b = r * 100, g * 100, b * 100
    x = (r * 0.4124 + g * 0.3576 + b * 0.1805) / 95.047
    y = (r * 0.2126 + g * 0.7152 + b * 0.0722) / 100.0
    z = (r * 0.0193 + g * 0.1192 + b * 0.9505) / 108.883
    x = x ** (1 / 3) if x > 0.008856 else 7.787 * x + 16 / 116
    y = y ** (1 / 3) if y > 0.008856 else 7.787 * y + 16 / 116
    z = z ** (1 / 3) if z > 0.008856 else 7.787 * z + 16 / 116
    return 116 * y - 16, 500 * (x - y), 200 * (y - z)


def _lab_distance_sq(lab1: Tuple[float, float, float],
                     lab2: Tuple[float, float, float]) -> float:
    dl = lab1[0] - lab2[0]
    da = lab1[1] - lab2[1]
    db = lab1[2] - lab2[2]
    return 0.2 * dl * dl + 3 * da * da + 3 * db * db


def _rgb_distance_sq(c1: Sequence[int], c2: Sequence[int]) -> float:
    return ((c1[0] - c2[0]) ** 2 + (c1[1] - c2[1]) ** 2 + (c1[2] - c2[2]) ** 2)


# 预计算各调色板的 Lab 值，避免逐像素重复计算（JS 版每次都算，这里做等价优化）
_PALETTE_LABS = {
    mode: [rgb_to_lab(c[0], c[1], c[2]) for c in palette]
    for mode, palette in PALETTES.items()
}


def find_closest(r: float, g: float, b: float, mode: str) -> Tuple[int, int, int, int]:
    """返回调色板中最接近的颜色元组 (r, g, b, value)。"""
    palette = PALETTES.get(mode, RGB_PALETTE)
    # 蓝色特殊情况（仅限六色等非三/四色模式）
    if mode not in ("fourColor", "threeColor") and r < 50 and g < 150 and b > 100:
        return RGB_PALETTE[4]
    if mode == "BWR":
        best = palette[0]
        best_d = _rgb_distance_sq((r, g, b), best)
        for color in palette[1:]:
            d = _rgb_distance_sq((r, g, b), color)
            if d < best_d:
                best_d, best = d, color
        return best
    lab = rgb_to_lab(r, g, b)
    labs = _PALETTE_LABS.get(mode, _PALETTE_LABS["sixColor"])
    best = palette[0]
    best_d = float("inf")
    for i, color_lab in enumerate(labs):
        d = _lab_distance_sq(lab, color_lab)
        if d < best_d:
            best_d, best = d, palette[i]
    return best


# ---------------------------------------------------------------------------
# 对比度调整
# ---------------------------------------------------------------------------
def adjust_contrast(pixels: bytearray, factor: float) -> bytearray:
    if factor == 1.0:
        return pixels
    for i in range(len(pixels)):
        v = (pixels[i] - 128) * factor + 128
        pixels[i] = 0 if v < 0 else 255 if v > 255 else int(v)
    return pixels


# ---------------------------------------------------------------------------
# 误差扩散抖动
# ---------------------------------------------------------------------------
# (dx, dy, 分子)，分母在调用时给出
_KERNELS = {
    "floydSteinberg": ([(1, 0, 7), (-1, 1, 3), (0, 1, 5), (1, 1, 1)], 16),
    "atkinson": ([(1, 0, 1), (2, 0, 1), (-1, 1, 1), (0, 1, 1),
                  (1, 1, 1), (0, 2, 1)], 8),
    "stucki": ([(1, 0, 8), (2, 0, 4), (-2, 1, 2), (-1, 1, 4), (0, 1, 8),
                (1, 1, 4), (2, 1, 2), (-2, 2, 1), (-1, 2, 2), (0, 2, 4),
                (1, 2, 2), (2, 2, 1)], 42),
    "jarvis": ([(1, 0, 7), (2, 0, 5), (-2, 1, 3), (-1, 1, 5), (0, 1, 7),
                (1, 1, 5), (2, 1, 3), (-2, 2, 1), (-1, 2, 3), (0, 2, 5),
                (1, 2, 3), (2, 2, 1)], 48),
}

_BAYER_MATRIX = (
    (0, 32, 8, 40, 2, 34, 10, 42),
    (48, 16, 56, 24, 50, 18, 58, 26),
    (12, 44, 4, 36, 14, 46, 6, 38),
    (60, 28, 52, 20, 62, 30, 54, 22),
    (3, 35, 11, 43, 1, 33, 9, 41),
    (51, 19, 59, 27, 49, 17, 57, 25),
    (15, 47, 7, 39, 13, 45, 5, 37),
    (63, 31, 55, 23, 61, 29, 53, 21),
)


def _clamp(v: float) -> int:
    return 0 if v < 0 else 255 if v > 255 else int(v)


def dither(pixels: bytearray, width: int, height: int,
           algorithm: str, strength: float, mode: str) -> bytearray:
    """对 RGB 像素序列执行抖动，返回量化到调色板后的 RGB 序列。"""
    if algorithm == "none":
        out = bytearray(pixels)
        for i in range(0, len(out), 3):
            c = find_closest(out[i], out[i + 1], out[i + 2], mode)
            out[i], out[i + 1], out[i + 2] = c[0], c[1], c[2]
        return out

    out = bytearray(pixels)
    if algorithm == "bayer":
        for y in range(height):
            row = y % 8
            base = y * width * 3
            for x in range(width):
                idx = base + x * 3
                threshold = (_BAYER_MATRIX[row][x % 8] / 64.0) * 255.0
                delta = (threshold - 127.5) * strength
                r = _clamp(out[idx] + delta)
                g = _clamp(out[idx + 1] + delta)
                b = _clamp(out[idx + 2] + delta)
                c = find_closest(r, g, b, mode)
                out[idx], out[idx + 1], out[idx + 2] = c[0], c[1], c[2]
        return out

    kernel, divisor = _KERNELS[algorithm]
    # 用浮点缓冲累积误差
    temp = [float(v) for v in pixels]
    for y in range(height):
        for x in range(width):
            idx = (y * width + x) * 3
            r, g, b = temp[idx], temp[idx + 1], temp[idx + 2]
            c = find_closest(r, g, b, mode)
            out[idx], out[idx + 1], out[idx + 2] = c[0], c[1], c[2]
            er = (r - c[0]) * strength
            eg = (g - c[1]) * strength
            eb = (b - c[2]) * strength
            for dx, dy, num in kernel:
                nx, ny = x + dx, y + dy
                if 0 <= nx < width and 0 <= ny < height:
                    nidx = (ny * width + nx) * 3
                    temp[nidx] = _clamp(temp[nidx] + er * num / divisor)
                    temp[nidx + 1] = _clamp(temp[nidx + 1] + eg * num / divisor)
                    temp[nidx + 2] = _clamp(temp[nidx + 2] + eb * num / divisor)
    return out


# ---------------------------------------------------------------------------
# 像素打包（与 processImageData 一致）
# ---------------------------------------------------------------------------
def process_image_data(pixels: bytearray, width: int, height: int,
                       mode: str) -> bytearray:
    """将量化后的 RGB 像素打包为屏幕 RAM 数据。"""
    result = bytearray()
    if mode == "sixColor":
        result = bytearray(math.ceil(width * height / 2))
        for y in range(height):
            for x in range(width):
                i = (y * width + x) * 3
                c = find_closest(pixels[i], pixels[i + 1], pixels[i + 2], mode)
                ni = (y * width + x) >> 1
                if x % 2 == 0:
                    result[ni] |= (c[3] << 4)
                else:
                    result[ni] |= c[3]
    elif mode == "fourColor":
        result = bytearray(math.ceil(width * height / 4))
        for y in range(height):
            for x in range(width):
                i = (y * width + x) * 3
                c = find_closest(pixels[i], pixels[i + 1], pixels[i + 2], mode)
                ni = (y * width + x) >> 2
                shift = 6 - (x % 4) * 2
                result[ni] |= (c[3] << shift)
    elif mode == "blackWhiteColor":
        byte_width = math.ceil(width / 8)
        result = bytearray(byte_width * height)
        for y in range(height):
            for x in range(width):
                i = (y * width + x) * 3
                gray = round(0.299 * pixels[i] + 0.587 * pixels[i + 1] + 0.114 * pixels[i + 2])
                bit = 1 if gray >= 140 else 0
                byte_index = y * byte_width + (x >> 3)
                result[byte_index] |= (bit << (7 - (x % 8)))
    elif mode == "threeColor":
        byte_width = math.ceil(width / 8)
        bw = bytearray(height * byte_width)
        red = bytearray(height * byte_width)
        for y in range(height):
            for x in range(width):
                i = (y * width + x) * 3
                r, g, b = pixels[i], pixels[i + 1], pixels[i + 2]
                gray = round(0.299 * r + 0.587 * g + 0.114 * b)
                bw_bit = 1 if gray >= 140 else 0
                bi = y * byte_width + (x >> 3)
                bm = 1 << (7 - (x % 8))
                if bw_bit:
                    bw[bi] |= bm
                else:
                    bw[bi] &= ~bm
                red_bit = 0 if (r > 160 and r > g and r > b) else 1
                if red_bit:
                    red[bi] |= bm
                else:
                    red[bi] &= ~bm
        result = bw + red
    else:
        raise ValueError("未知颜色模式: %s" % mode)
    return result


def convert_uc8159(black_white: bytes, red: bytes) -> bytearray:
    """UC8159 (7 色驱动) 使用 4bpp，黑/红两平面合并为逐像素色值。"""
    half = len(black_white)
    out = bytearray(half * 4)
    idx = 0
    for i in range(half):
        bd, cd = black_white[i], red[i]
        for _ in range(4):  # 每轮处理 2 个像素
            data = 0
            if not (cd & 0x80):
                data = 0x04       # 红
            elif not (bd & 0x80):
                data = 0x00       # 黑
            else:
                data = 0x03       # 白
            data = (data << 4) & 0xFF
            bd = (bd << 1) & 0xFF
            cd = (cd << 1) & 0xFF
            if not (cd & 0x80):
                data |= 0x04
            elif not (bd & 0x80):
                data |= 0x00
            else:
                data |= 0x03
            bd = (bd << 1) & 0xFF
            cd = (cd << 1) & 0xFF
            out[idx] = data
            idx += 1
    return out


# ---------------------------------------------------------------------------
# 打包数据的预览还原（decodeProcessedData）
# ---------------------------------------------------------------------------
def decode_processed_data(data: bytes, width: int, height: int,
                          mode: str) -> bytearray:
    out = bytearray(width * height * 3)
    if mode == "sixColor":
        for y in range(height):
            for x in range(width):
                ni = (y * width + x) >> 1
                value = (data[ni] >> 4) & 0x0F if x % 2 == 0 else data[ni] & 0x0F
                color = next((c for c in RGB_PALETTE if c[3] == value), RGB_PALETTE[1])
                i = (y * width + x) * 3
                out[i], out[i + 1], out[i + 2] = color[0], color[1], color[2]
    elif mode == "fourColor":
        mapping = {0x00: (0, 0, 0), 0x01: (255, 255, 255),
                   0x03: (255, 0, 0), 0x02: (255, 255, 0)}
        for y in range(height):
            for x in range(width):
                ni = (y * width + x) >> 2
                shift = 6 - (x % 4) * 2
                value = (data[ni] >> shift) & 0x03
                color = mapping.get(value, (255, 255, 255))
                i = (y * width + x) * 3
                out[i], out[i + 1], out[i + 2] = color
    elif mode == "blackWhiteColor":
        byte_width = math.ceil(width / 8)
        for y in range(height):
            for x in range(width):
                bi = y * byte_width + (x >> 3)
                bit = (data[bi] >> (7 - (x % 8))) & 1
                v = 255 if bit else 0
                i = (y * width + x) * 3
                out[i] = out[i + 1] = out[i + 2] = v
    elif mode == "threeColor":
        byte_width = math.ceil(width / 8)
        bw_len = byte_width * height
        for y in range(height):
            for x in range(width):
                bi = y * byte_width + (x >> 3)
                bm = 1 << (7 - (x % 8))
                bw_bit = (data[bi] >> (7 - (x % 8))) & 1
                red_bit = (data[bw_len + bi] >> (7 - (x % 8))) & 1
                i = (y * width + x) * 3
                if not red_bit:
                    out[i], out[i + 1], out[i + 2] = 255, 0, 0
                else:
                    v = 255 if bw_bit else 0
                    out[i] = out[i + 1] = out[i + 2] = v
    return out


# ---------------------------------------------------------------------------
# RLE 压缩（与 rle.js 一致）
# ---------------------------------------------------------------------------
def rle_compress(data: bytes, max_literal_size: int = 128) -> bytearray:
    result = bytearray()
    i = 0
    n = len(data)
    while i < n:
        run_len = 1
        while i + run_len < n and run_len < 130 and data[i + run_len] == data[i]:
            run_len += 1
        if run_len >= 3:
            result.append(0x80 | (run_len - 3))
            result.append(data[i])
            i += run_len
        else:
            start = i
            literal_len = 0
            while i < n and literal_len < max_literal_size:
                if i + 2 < n and data[i] == data[i + 1] == data[i + 2]:
                    break
                literal_len += 1
                i += 1
            if literal_len == 0:
                result.append(0x00)
                result.append(data[i])
                i += 1
            else:
                result.append(literal_len - 1)
                result.extend(data[start:start + literal_len])
    return result


def rle_compress_mtu(data: bytes, max_chunk_size: int) -> List[bytearray]:
    """整段 RLE 压缩后，在码字边界处切块，保证每块都是完整 RLE 流。"""
    max_lit = min(max_chunk_size - 1, 128)
    if max_lit < 1:
        max_lit = 1
    compressed = rle_compress(data, max_lit)
    chunks: List[bytearray] = []
    i = 0
    start = 0
    n = len(compressed)
    while i < n:
        control = compressed[i]
        code_len = 2 if (control & 0x80) else control + 2
        if i - start + code_len > max_chunk_size and i > start:
            chunks.append(bytearray(compressed[start:i]))
            start = i
        i += code_len
    if i > start:
        chunks.append(bytearray(compressed[start:i]))
    return chunks


def split_chunks(data: bytes, chunk_size: int) -> List[bytes]:
    return [data[i:i + chunk_size] for i in range(0, len(data), chunk_size)]


def build_write_payload(chunk: bytes, *, is_bw: bool, is_first: bool,
                        rle_supported: bool, use_rle: bool) -> bytes:
    """构造 WRITE_IMG 命令的数据部分（首字节为控制标志）。"""
    if rle_supported:
        flag = (0x00 if is_bw else 0x01) | (0x02 if is_first else 0x00) \
               | (0x04 if use_rle else 0x00)
    else:
        flag = (0x0F if is_bw else 0x00) | (0x00 if is_first else 0xF0)
    return bytes([flag]) + bytes(chunk)


def load_source_image(file_path: str, max_side: Optional[int] = None):
    """加载源图：EXIF 方向校正 + 转 RGB；可选限制最大边以加速交互预览。"""
    from PIL import Image, ImageOps
    img = Image.open(file_path)
    img = ImageOps.exif_transpose(img).convert("RGB")
    if max_side and max(img.size) > max_side:
        ratio = max_side / max(img.size)
        img = img.resize((max(1, round(img.width * ratio)),
                          max(1, round(img.height * ratio))),
                         Image.Resampling.LANCZOS)
    return img


def render_view(img, width: int, height: int, scale: float = 1.0,
                ox: float = 0.0, oy: float = 0.0,
                contrast: float = 1.0,
                fill: Tuple[int, int, int] = (255, 255, 255)) -> bytearray:
    """
    按视图变换（缩放 + 平移）把源图取景成 width×height 的 RGB 像素。

    scale : 相对"铺满画布"(cover) 的倍率；1.0 = 铺满且居中（等同 ImageOps.fit）。
            >1 放大看细节，<1 缩小看全貌（超出部分用 fill 填充，默认白）。
    ox/oy : 归一化平移量，实际偏移 = ox*width / oy*height。正值使取景框左/上移，
            即画面内容朝右/下移动。
    contrast : 对比度（在取景后应用）。
    """
    from PIL import Image
    src_w, src_h = img.size
    base = max(width / src_w, height / src_h)
    eff = base * scale
    disp_w, disp_h = src_w * eff, src_h * eff
    left = (disp_w - width) / 2 - ox * width
    top = (disp_h - height) / 2 - oy * height
    # 在源图坐标系中直接采样可见窗口：输出恒为 width×height，
    # 高倍缩放也不会变慢；EXTENT 对越界区域用 fill 填充。
    box = (left / eff, top / eff,
           (left + width) / eff, (top + height) / eff)
    view = img.transform((width, height), Image.Transform.EXTENT, box,
                         resample=Image.Resampling.BICUBIC, fillcolor=fill)
    pixels = bytearray(view.tobytes())
    adjust_contrast(pixels, contrast)
    return pixels


def process_pixels(pixels: bytearray, width: int, height: int,
                   algorithm: str, strength: float, mode: str):
    """抖动 -> 打包 -> 解码回 RGB 预览像素。"""
    quantized = dither(pixels, width, height, algorithm, strength, mode)
    processed = process_image_data(quantized, width, height, mode)
    preview = decode_processed_data(processed, width, height, mode)
    return processed, quantized, preview


def prepare_image_for_display(file_path: str, width: int, height: int,
                              algorithm: str, strength: float,
                              contrast: float, mode: str,
                              view=None, source=None):
    """
    加载图片 -> 取景(缩放/平移) -> 抖动 -> 打包。
    返回 (打包数据 processed, 量化后的 RGB 像素, 预览像素)。

    view   : 可选 (scale, ox, oy)；None 表示默认铺满居中。
    source : 可选已加载的源图，避免重复解码。
    """
    img = source if source is not None else load_source_image(file_path)
    scale, ox, oy = (1.0, 0.0, 0.0) if view is None else view
    pixels = render_view(img, width, height, scale, ox, oy, contrast)
    return process_pixels(pixels, width, height, algorithm, strength, mode)
