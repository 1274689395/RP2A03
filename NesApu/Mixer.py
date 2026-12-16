"""
混音与导出：把五个通道的声音合成一个波形，再写成 wav 文件。
"""

import math
import wave
from array import array

from .Channels import SAMPLE_RATE


def mix_sample(pulse1, pulse2, triangle, noise, dmc):
    """
    2A03 的非线性混音公式。两个方波走一路，三角波/噪声/DMC 走另一路，
    两路都不是简单相加，所以音量越大“压缩感”越明显——这就是那个味儿。
    """
    pulse = pulse1 + pulse2
    pulse_out = 95.88 / (8128 / pulse + 100) if pulse > 0 else 0.0
    tnd = triangle / 8227 + noise / 12241 + dmc / 22638
    tnd_out = 159.79 / (1 / tnd + 100) if tnd > 0 else 0.0
    return pulse_out + tnd_out


def high_pass(buf, cutoff=37.0, sr=SAMPLE_RATE):
    """真机输出端的一阶高通滤波，用来去掉直流偏置"""
    a = math.exp(-2 * math.pi * cutoff / sr)
    out, y, prev = [], 0.0, 0.0
    for x in buf:
        y = a * (y + x - prev)
        prev = x
        out.append(y)
    return out


def normalize(buf, peak=0.9):
    """整体缩放到指定峰值，避免削波"""
    factor = peak / (max(abs(x) for x in buf) or 1.0)
    return [x * factor for x in buf]


def mix(channels):
    """channels 是 render_channels 用的那个字典，返回 -1~1 的最终波形"""
    mixed = []
    for p1, p2, tri, noi, dmc in zip(channels["pulse1"], channels["pulse2"],
                                     channels["triangle"], channels["noise"], channels["dmc"]):
        mixed.append(mix_sample(p1, p2, tri, noi, dmc))
    return normalize(high_pass(mixed))


def write_wav(path, samples, sr=SAMPLE_RATE):
    """把 -1~1 的浮点波形写成 16bit 单声道 wav"""
    data = array('h', (max(-32767, min(32767, int(s * 32767))) for s in samples))
    with wave.open(path, 'w') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(data.tobytes())
